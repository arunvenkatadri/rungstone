TYPE ST_DoseRecipe :
STRUCT
    sName      : STRING[20];   // recipe name shown on the HMI
    rSetpoint  : LREAL;        // litres
    nRetries   : INT := 2;
    tSettle    : TIME := T#2S; // wait before the level is read
END_STRUCT
END_TYPE

{attribute 'qualified_only'}
{attribute 'strict'}
TYPE E_DoseState : (
    Idle := 0,
    Filling := 10,
    Draining := 30,
    Fault := SHL(INT#1, 8)
) INT;
END_TYPE
