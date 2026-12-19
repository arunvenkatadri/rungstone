(* Authored for Rungstone's motion tests. Pattern: an array of axes driven by arrays of MC_Power and MC_Halt
   in a FOR loop, and one move per axis element. ax[1] and ax[2] are different axes. *)
PROGRAM PRG_ArrayAxes
  VAR
    ax : ARRAY[1..2] OF AXIS_REF;
    pw : ARRAY[1..2] OF MC_Power;
    hl : ARRAY[1..2] OF MC_Halt;
    mvA : MC_MoveAbsolute;
    mvB : MC_MoveAbsolute;
    i : INT;
    bOn : BOOL;
    bStop : BOOL;
    bGoA : BOOL;
    bGoB : BOOL;
    bAlarm : BOOL;
    lrPosA : LREAL;
    lrPosB : LREAL;
    lrVel : LREAL;
  END_VAR
  FOR i := 1 TO 2 DO
    pw[i](Axis := ax[i], Enable := bOn);
    hl[i](Axis := ax[i], Execute := bStop);
    IF pw[i].Error OR hl[i].Error THEN
      bAlarm := TRUE;
    END_IF
  END_FOR
  mvA(Axis := ax[1], Execute := bGoA, Position := lrPosA, Velocity := lrVel);
  mvB(Axis := ax[2], Execute := bGoB, Position := lrPosB, Velocity := lrVel);
  IF mvA.Error THEN
    bAlarm := TRUE;
  END_IF
END_PROGRAM
