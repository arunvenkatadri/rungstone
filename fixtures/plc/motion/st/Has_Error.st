(* Authored fixture (Rungstone). Pattern seen in real TwinCAT samples: the axis error is read through a
   member this review does not recognise (HasError). The finding stays, marked unsure. *)
PROGRAM Has_Error
VAR
    Axis1 : AXIS_REF;
    fbPower : MC_Power;
    fbMove : MC_MoveAbsolute;
    bOn, bGo, bAlarm : BOOL;
    fPos, fVel : LREAL;
END_VAR

fbPower(Axis := Axis1, Enable := bOn, Enable_Positive := bOn, Enable_Negative := bOn);
fbMove(Axis := Axis1, Execute := bGo, Position := fPos, Velocity := fVel);
bAlarm := Axis1.McToPlc.Std.HasError;
END_PROGRAM
