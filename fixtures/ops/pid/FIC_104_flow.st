(* Authored fixture: CODESYS Util PID instance for a flow loop. *)
PROGRAM FlowControl
VAR
    fbFIC104 : PID := (KP := 0.4, TN := 1.6, TV := 0.0, Y_MIN := 0.0, Y_MAX := 100.0);
    rFlowPV : REAL;
    rFlowSP : REAL := 42.0;
    rValveOut : REAL;
END_VAR

fbFIC104(ACTUAL := rFlowPV, SET_POINT := rFlowSP, MANUAL := FALSE, RESET := FALSE);
rValveOut := fbFIC104.Y;
END_PROGRAM
