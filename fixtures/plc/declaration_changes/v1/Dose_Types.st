TYPE ST_DoseRecipe :
STRUCT
    sName      : STRING[20];   // recipe name shown on the HMI
    rSetpoint  : REAL;         // litres
    nRetries   : INT := 2;
END_STRUCT
END_TYPE

{attribute 'qualified_only'}
TYPE E_DoseState : (
    Idle := 0,
    Filling := 10,
    Draining := 20
) INT;
END_TYPE
