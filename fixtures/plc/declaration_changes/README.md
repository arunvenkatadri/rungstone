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

Second set, from the review of the first:

- `Mixer_Types.st`: one `TYPE` block declaring five types (two structs, two enums, a subrange). `ST_Blade.nCycles`
  initial value 2 to 5; enum `E_MixMode` values reordered with no numbers written (so each is renumbered);
  enum `E_Speed` base type INT to DINT and default `Slow` to `Fast`; `ST_Tank` members `sName` and `rLevel`
  swapped, `aLimits` (initial value over two lines) bound 1..2 to 1..3, and `aZones`, an array of STRUCT,
  bound 0..1 to 0..3.
- `Mixer_Data.scl`: a data block whose declaration initial value changes from 3 to 4.
- `Mixer_Ctl_AOI.L5X`: `ExecutePrescan` false to true, inputs `Cmd_Open` and `Fbk_Open` swapped, `Speeds`
  Dimensions 8 to 4, Constant false to true and a new description, `Mode_Word` Radix Decimal to Hex.

Third set, from the second review:

- `Filler_Codes.scl`: SCL quoted names that hold `//`, `(*` and `;` (`"//- error codes"`, `"(* not a comment"`,
  `"Step (1); main"`), and an initial value over two lines with a comment holding a double quote. UDT member
  `a` Int to DInt; constant `ERR_A` value 16#8001 to 16#8011; constant `ERR_C` Word to DWord.
