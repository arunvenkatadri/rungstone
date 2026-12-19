(* Authored for Rungstone's motion review tests: one axis driven the way the checks expect.
   PLCopen blocks as in Beckhoff Tc2_MC2 / CODESYS SoftMotion. Not taken from any machine. *)
PROGRAM Axis_Good
  VAR_INPUT
    bStartReq : BOOL;          (* operator start *)
    bStopReq : BOOL;           (* operator stop *)
    bResetReq : BOOL;          (* fault reset *)
    bLimitFwdOk : BOOL;        (* forward limit switch, made = healthy *)
    bLimitBwdOk : BOOL;        (* backward limit switch, made = healthy *)
    stRecipe : ST_Recipe;      (* target position and dynamics *)
  END_VAR
  VAR
    AxisX : AXIS_REF;
    fbPower : MC_Power;
    fbHome : MC_Home;
    fbMove : MC_MoveAbsolute;
    fbStop : MC_Halt;
    fbReset : MC_Reset;
    nStep : INT;
    bHomed : BOOL;
    bFault : BOOL;
    lrTarget : LREAL;
  END_VAR

  bFault := fbPower.Error OR fbHome.Error OR fbMove.Error OR fbStop.Error OR fbReset.Error;

  fbPower(Axis := AxisX, Enable := NOT bFault OR bResetReq, Enable_Positive := bLimitFwdOk,
          Enable_Negative := bLimitBwdOk);

  lrTarget := LIMIT(stRecipe.lrMin, stRecipe.lrPos, stRecipe.lrMax);

  CASE nStep OF
    0:  (* wait for power, then reference *)
        IF fbPower.Status AND NOT bFault THEN
          nStep := 10;
        END_IF
    10: fbHome.Execute := TRUE;
        IF fbHome.Done THEN
          fbHome.Execute := FALSE;
          bHomed := TRUE;
          nStep := 20;
        ELSIF fbHome.Error OR fbHome.CommandAborted THEN
          fbHome.Execute := FALSE;
          nStep := 90;
        END_IF
    20: IF bStartReq AND bHomed THEN
          nStep := 30;
        END_IF
    30: fbMove.Execute := TRUE;
        IF fbMove.Done THEN
          fbMove.Execute := FALSE;
          nStep := 20;
        ELSIF fbMove.Error OR fbMove.CommandAborted THEN
          fbMove.Execute := FALSE;
          nStep := 90;
        END_IF
    90: (* fault: reset, then reference again *)
        bHomed := FALSE;
        fbReset.Execute := bResetReq;
        IF fbReset.Done THEN
          fbReset.Execute := FALSE;
          nStep := 0;
        END_IF
  ELSE
    nStep := 90;
  END_CASE

  IF bStopReq OR bFault THEN
    fbMove.Execute := FALSE;
    fbStop.Execute := TRUE;
  ELSE
    fbStop.Execute := FALSE;
  END_IF

  fbHome(Axis := AxisX, Position := stRecipe.lrHomePos);
  fbMove(Axis := AxisX, Position := lrTarget, Velocity := stRecipe.lrVel, Acceleration := stRecipe.lrAcc,
         Deceleration := stRecipe.lrAcc);
  fbStop(Axis := AxisX, Deceleration := stRecipe.lrStopDec);
  fbReset(Axis := AxisX);
END_PROGRAM
