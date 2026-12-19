(* Authored fixture (Rungstone). Pattern seen in real TwinCAT samples: the power blocks bind their error
   outputs to nothing (Error =>, ErrorID =>). An output bound to nothing is not read. *)
PROGRAM Empty_Binding
VAR CONSTANT
    MASTER : INT := 1;
    SLAVE : INT := 2;
END_VAR
VAR
    Axes : ARRAY[1..2] OF AXIS_REF;
    McPower : ARRAY[1..2] OF MC_Power;
    McMove : MC_MoveVelocity;
    McHalt : MC_Halt;
    bOn, bGo, bHalt, bMoveErr : BOOL;
    nHaltErr : UDINT;
    fVelo : LREAL;
END_VAR

McPower[MASTER](Axis := Axes[MASTER], Enable := bOn, Enable_Positive := bOn, Enable_Negative := bOn,
    Status =>, Error =>, ErrorID =>);
McPower[SLAVE](Axis := Axes[SLAVE], Enable := bOn, Enable_Positive := bOn, Enable_Negative := bOn,
    Status =>, Error =>, ErrorID => );
McMove(Axis := Axes[MASTER], Execute := bGo, Velocity := fVelo, Error => bMoveErr);
McHalt(Axis := Axes[SLAVE], Execute := bHalt, Error =>, ErrorID => nHaltErr);
END_PROGRAM
