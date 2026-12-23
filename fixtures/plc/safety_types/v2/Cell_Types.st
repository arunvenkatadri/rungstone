TYPE LightCurtain_Cfg :
STRUCT
    MuteWindowKv : INT; (* Window before a trip Ke *)
    BeamCountKv : INT;
END_STRUCT
END_TYPE

TYPE ST_Station :
STRUCT
    CurtainSetKv : LightCurtain_Cfg;
    PartCount : INT;
END_STRUCT
END_TYPE

TYPE ST_Zone :
STRUCT
    ZoneGuardKv : SAFEBOOL;
END_STRUCT
END_TYPE

TYPE E_EStopState : (StIdleKv := 0, StTrippedKv := 2) INT;
END_TYPE

TYPE ST_Belt :
STRUCT
    BeltSpeed : INT;
END_STRUCT
END_TYPE
