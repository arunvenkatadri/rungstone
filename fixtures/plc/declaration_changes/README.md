# Declaration changes fixture

Two versions of the declarations of a small dosing skid, written for Rungstone's tests (original content).
Each file reproduces the shape of a declaration that real exports hold and that `diff` used to report as
"no changes":

- `Dose_Types.st` (CODESYS-style text types): `ST_DoseRecipe.rSetpoint` REAL to LREAL and a new member
  `tSettle`; enum `E_DoseState` gets value `Draining` 20 to 30, a new value `Fault` and the pragma
  `{attribute 'strict'}`.
- `Batch_Log.scl` (STEP 7 Classic SCL source): `UDT_Batch` gets a member `Operator`; the data block
  `DB_Batches`, declared as `STRUCT ... END_STRUCT` with no `VAR` section, gets `LastError` and its array
  bound moves from 1 to 0.
- `I_Valve.TcIO` (TwinCAT interface): method `Open` gets an input `tTimeout`, method `Close` is new, and
  property `IsOpen` gets a `Set` accessor.
- `Valve_Ctl_AOI.L5X` (Logix AOI export): revision 1.0 to 1.1, `ExternalAccess` on three parameters goes
  from `None` to `Read/Write` (inputs) and `Read Only` (output), and output `Fault` is new.
