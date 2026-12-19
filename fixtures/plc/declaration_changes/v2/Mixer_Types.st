(* Mixer types: several types in one TYPE block, as CODESYS and Beremiz projects write them *)
TYPE
  ST_Blade : STRUCT
    rSpeed : REAL;
    nCycles : INT := 5;
    sTag : STRING := 'M1;blade';
  END_STRUCT;
  E_MixMode : (Manual, Auto, Off) INT;
  E_Speed : (Slow := 1, Fast := 2) DINT := Fast;
  T_Pct : INT (0..100);
  ST_Tank EXTENDS ST_Blade : STRUCT
    rLevel : REAL;
    sName : STRING(20);
    aLimits : ARRAY [1..3] OF REAL := [10.0,
                                      50.0, 90.0];
    aZones : ARRAY [0..3] OF STRUCT
      bHeat : BOOL;
      rTemp : REAL;
    END_STRUCT;
  END_STRUCT;
END_TYPE
