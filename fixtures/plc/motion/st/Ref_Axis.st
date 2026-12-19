(* Authored for Rungstone's motion tests. Pattern: a function block that holds its axis by reference; the
   caller (not in this file) owns power-on, stop and the axis error. fbRel's Error is read, fbVel's is not. *)
FUNCTION_BLOCK FB_RefAxis
  VAR_INPUT
    bGo : BOOL;
    bRun : BOOL;
    lrDist : LREAL;
    lrVel : LREAL;
  END_VAR
  VAR_OUTPUT
    bFault : BOOL;
  END_VAR
  VAR
    refAxis : REFERENCE TO AXIS_REF;
    fbRel : MC_MoveRelative;
    fbVel : MC_MoveVelocity;
  END_VAR
  fbRel(Axis := refAxis, Execute := bGo, Distance := lrDist, Velocity := lrVel);
  fbVel(Axis := refAxis, Execute := bRun, Velocity := lrVel);
  bFault := fbRel.Error;
END_FUNCTION_BLOCK
