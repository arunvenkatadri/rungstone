(* Authored for Rungstone's motion tests. Pattern: arrays of motion blocks indexed by named constants
   (master and slave), a step sequence that clears Execute on Busy and moves on when Busy drops, and the move's
   Error never read. The gearing block's error is read. *)
PROGRAM PRG_ArrayBlocks
  VAR CONSTANT
    MASTER : INT := 1;
    SLAVE : INT := 2;
  END_VAR
  VAR
    Axes : ARRAY[1..2] OF AXIS_REF;
    Power : ARRAY[1..2] OF MC_Power;
    Move : ARRAY[1..2] OF MC_MoveAbsolute;
    Gear : MC_GearIn;
    nStep : INT;
    bOn : BOOL;
    bAlarm : BOOL;
    lrTarget : LREAL;
    lrVel : LREAL;
  END_VAR
  Power[MASTER](Axis := Axes[MASTER], Enable := bOn);
  Power[SLAVE](Axis := Axes[SLAVE], Enable := bOn);
  CASE nStep OF
    10:
      Move[MASTER].Execute := TRUE;
      IF Move[MASTER].Busy THEN
        Move[MASTER].Execute := FALSE;
        nStep := 20;
      END_IF
    20:
      IF NOT Move[MASTER].Busy THEN
        nStep := 30;
      END_IF
    30:
      Gear.Execute := TRUE;
  END_CASE
  Move[MASTER](Axis := Axes[MASTER], Position := lrTarget, Velocity := lrVel);
  Gear(Master := Axes[MASTER], Slave := Axes[SLAVE], RatioNumerator := 1, RatioDenominator := 1);
  IF Gear.Error OR Power[MASTER].Error OR Power[SLAVE].Error THEN
    bAlarm := TRUE;
  END_IF
END_PROGRAM
